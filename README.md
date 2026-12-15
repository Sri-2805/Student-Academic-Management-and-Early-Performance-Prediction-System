# Student Academic Prediction

Flask application for student, faculty, and administrator academic workflows,
including checkpoint-based academic risk estimates.

## Local setup

1. Copy `.env.example` to `.env` and set a strong `SECRET_KEY` and the MySQL
   connection values (`DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, and
   `DB_NAME`). Do not commit `.env`.
2. Install dependencies in the project virtual environment:

   ```powershell
   .\venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Apply database migrations:

   ```powershell
   .\venv\Scripts\python.exe -m flask --app app db upgrade
   ```

4. Create the first administrator and start the local development server:

   ```powershell
   .\venv\Scripts\python.exe -m flask --app app create-admin
   .\venv\Scripts\python.exe app.py
   ```

The local server uses Flask's development server and is not intended for
production deployment.

## Academic prediction workflow

The administrator can open **Prediction models** to train/compare models and
generate checkpoint predictions. The equivalent commands are:

```powershell
.\venv\Scripts\python.exe -m flask --app app train-models
.\venv\Scripts\python.exe -m flask --app app run-predictions
```

Training requires completed semester outcomes for at least eight distinct
students and at least one held-out training student with an `At Risk` outcome.
The evaluation holds out whole students, so records for one student cannot
appear in both training and test partitions. The target definition and
held-out metrics are recorded with each model version. Trained artifacts are
stored under the private `instance\ml_models` directory; do not serve this
directory as static content or load artifacts from untrusted sources.

Prediction runs use the configured checkpoints and only create estimates
after a checkpoint has passed and assessment or attendance evidence is
available. Repeated runs with unchanged evidence and model versions do not add
duplicate history records. Model explanation factors are feature perturbation
associations, not causal findings.

## Fictional demo data

The seeder refuses to run on non-SQLite databases. In PowerShell, point
`DATABASE_URL` at a dedicated local database, apply the schema, and then create
the requested 1,000 students, 50 faculty members, and 60 courses:

```powershell
$env:DATABASE_URL = "sqlite:///instance/demo_academic.sqlite"
.\venv\Scripts\python.exe -m flask --app app db upgrade
.\venv\Scripts\python.exe -m flask --app app seed-demo-data --confirm
.\venv\Scripts\python.exe app.py
```

`DATABASE_URL` overrides the MySQL connection only for the current PowerShell
session. Keep the override set while running the demo app; remove it only after
stopping the app to return to MySQL. Do not point it at a production or personal
academic database before seeding. The catalog contains eight semesters of CSE
courses, and faculty assignments are matched to specializations. Generated
academic results are derived from synthetic marks rather than random prediction
labels. Pending accounts receive unique unusable initial passwords; activation
links must be exported and distributed privately.

## Other features

- Role-scoped student and faculty dashboards, assessments, marks, attendance,
  enrollment management, academic-period management, and bulk CSV student
  import.
- Configurable academic thresholds, reviewed attendance adjustments,
  notifications, early warnings, and faculty support-action tracking.
- Student performance timeline, attendance-vs-marks view, prediction history,
  and downloadable individual PDF reports.
- Administrator course-risk heatmap and paginated audit log.
- Email notices remain queued until an email delivery service is configured.

## Tests

Tests use isolated SQLite databases and do not seed or modify the configured
MySQL database:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```
