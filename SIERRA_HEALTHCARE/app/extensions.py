from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect


from SIERRA_HEALTHCARE.app.independent.database import IsolatedSession

db = SQLAlchemy(session_options={"class_": IsolatedSession})
migrate = Migrate(compare_type=True)
login_manager = LoginManager()
csrf = CSRFProtect()
