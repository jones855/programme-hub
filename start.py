"""First run: python start.py  (creates your admin account, loads 2026, starts the app)."""
import getpass
from hub import create_app
from hub.cli import seed_2026
from hub.core import one
from hub.public import create_user

app = create_app()
with app.app_context():
    if not one("SELECT 1 FROM users WHERE is_super=1"):
        print("Create your administrator account.")
        name = input("Your name: ").strip()
        email = input("Your email: ").strip()
        password = ""
        while len(password) < 10:
            password = getpass.getpass("Password (10+ characters, hidden as you type): ")
        create_user(name, email, password, is_super=1)
    seed_2026()
print("\nOpen http://127.0.0.1:5000 in your browser. Press Ctrl+C to stop.\n")
app.run(port=5000)
