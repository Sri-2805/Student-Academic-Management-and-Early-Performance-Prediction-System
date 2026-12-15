
from flask import Flask, redirect, url_for
from config import Config
from extensions import db, login_manager, migrate, csrf


def create_app():

    app = Flask(__name__)

    # Load configuration
    app.config.from_object(Config)

    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)

    # Import database models
    import models

    # Import application routes
    from routes.auth import auth_bp
    from routes.admin import admin_bp
    from routes.faculty import faculty_bp
    from routes.student import student_bp

    # Register blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(faculty_bp)
    app.register_blueprint(student_bp)

    # Home route
    @app.route("/")
    def home():
        return redirect(url_for("auth.login"))

    return app


# Create Flask application
app = create_app()


# Run application
if __name__ == "__main__":
    app.run(debug=True)

