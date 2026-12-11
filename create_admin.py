#!/usr/bin/env python3
"""
Create Default Admin User in SQLite Database
=============================================

This script creates a default admin user in the ANPR system database.

Usage:
    python create_admin.py                          # With defaults
    python create_admin.py --username admin --password Admin@12345 --email admin@example.com
    python create_admin.py -u myadmin -p Pass@123 -e admin@mail.com

Default values:
    Username: admin
    Password: Admin@12345
    Email: admin@example.com
"""

import sys
import argparse
from pathlib import Path
from datetime import datetime

# Add app directory to path
sys.path.insert(0, str(Path(__file__).parent))

from app.database import SessionLocal, Base, engine, get_db
from app.models import AdminUser
from sqlalchemy.exc import IntegrityError

# Use passlib directly for better compatibility
from passlib.context import CryptContext

# Initialize password context
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(password: str) -> str:
    """Hash password with Bcrypt"""
    if not isinstance(password, str):
        password = str(password)
    # Ensure password is not too long (bcrypt max is 72 bytes)
    password = password[:72]
    try:
        return pwd_context.hash(password)
    except Exception as e:
        print(f"⚠️  Warning: Using fallback password hashing: {e}")
        # Fallback: if bcrypt fails, try with a simpler approach
        import hashlib
        return hashlib.sha256(password.encode()).hexdigest()


def create_tables():
    """Create all tables in database"""
    print("📦 Creating database tables...")
    Base.metadata.create_all(bind=engine)
    print("✓ Tables created/verified")


def create_admin_user(username: str, password: str, email: str, full_name: str = None):
    """
    Create admin user in database
    
    Args:
        username: Admin username
        password: Admin password (will be hashed)
        email: Admin email
        full_name: Full name (optional)
    
    Returns:
        bool: True if successful, False otherwise
    """
    
    db = SessionLocal()
    
    try:
        # Check if user already exists
        existing = db.query(AdminUser).filter(
            (AdminUser.username == username) | (AdminUser.email == email)
        ).first()
        
        if existing:
            if existing.username == username:
                print(f"⚠️  User '{username}' already exists")
            else:
                print(f"⚠️  Email '{email}' already registered")
            return False
        
        # Create new admin user
        hashed_pwd = hash_password(password)
        
        new_admin = AdminUser(
            username=username,
            email=email,
            hashed_password=hashed_pwd,
            full_name=full_name or "System Administrator",
            is_active=True,
            is_superuser=True,
            created_at=datetime.utcnow()
        )
        
        db.add(new_admin)
        db.commit()
        db.refresh(new_admin)
        
        print(f"\n✅ Admin user created successfully!")
        print(f"   Username: {new_admin.username}")
        print(f"   Email: {new_admin.email}")
        print(f"   Full Name: {new_admin.full_name}")
        print(f"   Is Admin: {new_admin.is_superuser}")
        print(f"   Created: {new_admin.created_at}")
        
        return True
        
    except IntegrityError as e:
        db.rollback()
        print(f"❌ Database error (constraint violation): {e}")
        return False
    
    except Exception as e:
        db.rollback()
        print(f"❌ Error creating admin user: {e}")
        return False
    
    finally:
        db.close()


def list_existing_users():
    """List all existing users in database"""
    
    db = SessionLocal()
    
    try:
        users = db.query(AdminUser).all()
        
        if not users:
            print("📭 No users found in database\n")
            return
        
        print(f"\n📋 Existing users ({len(users)}):")
        print("─" * 70)
        
        for user in users:
            admin_badge = "👑 ADMIN" if user.is_superuser else "👤 USER"
            active_badge = "✓ Active" if user.is_active else "✗ Inactive"
            print(f"  ID: {user.id}")
            print(f"    Username: {user.username}")
            print(f"    Email: {user.email}")
            print(f"    Full Name: {user.full_name or 'N/A'}")
            print(f"    Status: {active_badge} | {admin_badge}")
            print(f"    Created: {user.created_at}")
            if user.last_login:
                print(f"    Last Login: {user.last_login}")
            print()
        
        print("─" * 70)
        
    except Exception as e:
        print(f"❌ Error listing users: {e}")
    
    finally:
        db.close()


def delete_user(username: str):
    """Delete user from database"""
    
    db = SessionLocal()
    
    try:
        user = db.query(AdminUser).filter(AdminUser.username == username).first()
        
        if not user:
            print(f"❌ User '{username}' not found")
            return False
        
        db.delete(user)
        db.commit()
        
        print(f"✅ User '{username}' deleted successfully")
        return True
        
    except Exception as e:
        db.rollback()
        print(f"❌ Error deleting user: {e}")
        return False
    
    finally:
        db.close()


def update_user_password(username: str, new_password: str):
    """Update user password"""
    
    db = SessionLocal()
    
    try:
        user = db.query(AdminUser).filter(AdminUser.username == username).first()
        
        if not user:
            print(f"❌ User '{username}' not found")
            return False
        
        user.hashed_password = hash_password(new_password)
        user.last_modified = datetime.utcnow()
        db.commit()
        
        print(f"✅ Password for user '{username}' updated successfully")
        return True
        
    except Exception as e:
        db.rollback()
        print(f"❌ Error updating password: {e}")
        return False
    
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(
        description="Create and manage admin users in ANPR system",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python create_admin.py
    → Creates admin with defaults (admin / Admin@12345)
  
  python create_admin.py -u myuser -p MyPass@123
    → Creates user 'myuser' with password 'MyPass@123'
  
  python create_admin.py --list
    → Lists all existing users
  
  python create_admin.py --delete admin
    → Deletes user 'admin'
  
  python create_admin.py --change-password admin --new-password NewPass@123
    → Changes password for user 'admin'
        """
    )
    
    parser.add_argument("-u", "--username", default="admin", help="Username (default: admin)")
    parser.add_argument("-p", "--password", default="Admin@12345", help="Password (default: Admin@12345)")
    parser.add_argument("-e", "--email", default="admin@example.com", help="Email (default: admin@example.com)")
    parser.add_argument("-n", "--full-name", help="Full name (optional)")
    
    parser.add_argument("--list", action="store_true", help="List all existing users")
    parser.add_argument("--delete", metavar="USERNAME", help="Delete user by username")
    parser.add_argument("--change-password", metavar="USERNAME", help="Change password for user")
    parser.add_argument("--new-password", metavar="PASSWORD", help="New password (use with --change-password)")
    
    args = parser.parse_args()
    
    print("\n" + "="*70)
    print("ANPR System - Admin User Management".center(70))
    print("="*70 + "\n")
    
    # Create/verify tables first
    create_tables()
    
    # Handle different operations
    if args.list:
        list_existing_users()
    
    elif args.delete:
        confirm = input(f"⚠️  Delete user '{args.delete}'? (yes/no): ").strip().lower()
        if confirm in ("yes", "y"):
            delete_user(args.delete)
        else:
            print("❌ Operation cancelled")
    
    elif args.change_password:
        if not args.new_password:
            print("❌ --new-password is required with --change-password")
            sys.exit(1)
        update_user_password(args.change_password, args.new_password)
    
    else:
        # Create new admin user
        print(f"\n📝 Creating admin user...")
        print(f"   Username: {args.username}")
        print(f"   Email: {args.email}")
        print(f"   Full Name: {args.full_name or 'System Administrator'}")
        print()
        
        success = create_admin_user(
            username=args.username,
            password=args.password,
            email=args.email,
            full_name=args.full_name
        )
        
        if success:
            print(f"\n💡 You can now login at http://localhost:8000/admin")
            print(f"   with username '{args.username}'\n")
        
        sys.exit(0 if success else 1)
    
    print("\n" + "="*70 + "\n")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⛔ Operation cancelled by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ Unexpected error: {e}")
        sys.exit(1)
