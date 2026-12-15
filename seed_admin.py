
from getpass import getpass

from app import app
from extensions import db
from models.user import User


with app.app_context():

    print("CREATE ADMIN ACCOUNT")

    username = input("Admin username: ").strip()
    email = input("Admin email: ").strip()

    password = getpass("Admin password: ")
    confirm_password = getpass("Confirm password: ")

    if not username or not email:
        raise SystemExit("Username and email are required.")

    if len(password) < 12:
        raise SystemExit("Password must be at least 12 characters.")

    if password != confirm_password:
        raise SystemExit("Passwords do not match.")

    existing = User.query.filter(
        (User.username == username) | (User.email == email)
    ).first()

    if existing:
        raise SystemExit("Username or email already exists.")

    admin = User(
        username=username,
        email=email,
        role="admin",
        is_active=True
    )

    admin.set_password(password)

    db.session.add(admin)
    db.session.commit()

    print("Admin account created successfully!")
