# F1 Intelligence — Project Context for Codex

## What is the project?
F1 Intelligence is a **pre-race strategy and competitor analysis dashboard** built around historical Formula 1 data collected through the FastF1 Python library. It is also a Big Data Analytics coursework project, so large-scale data ingestion, storage, and processing are integral to the work.

Imagine I am a strategist at Red Bull preparing for the Bahrain Grand Prix. I want one place to explore historical performances for every team and driver, compare Red Bull against Ferrari or other rivals, and use those findings to inform our race preparation.

## What problem are we solving?
F1 performance information is spread across seasons, races, sessions, and data types. Comparing competitors fairly and translating historical evidence into pre-race decisions takes substantial data preparation. The project will bring this information together into an interactive, consistent analytical platform.

## What should the dashboard do?
- Let users filter by **season, Grand Prix, session, team, driver, and tire compound**, as appropriate.
- Compare teams and drivers on **race pace, lap and sector times, consistency, tire compounds, stint length, degradation trends, and pit-stop history**.
- Explore **telemetry** such as speed, throttle, braking, gears, and DRS, including side-by-side comparisons and circuit visuals.
- Examine **weather and track conditions** alongside performance.
- Provide a **pre-race recommendation** for likely suitable tire sequences and approximate pit-stop windows, with alternatives and an explanation grounded in historical data.

## Core goal
**Turn historical FastF1 data into practical, explainable pre-race intelligence:** help a strategist understand competitors' strengths and weaknesses and make evidence-based tire and pit-window plans.

Recommendations are **estimates**, not guarantees. Historical performance varies with car, driver, fuel, traffic, weather, and regulations; comparisons should acknowledge those limitations.

## Broad technical direction
Use **Python and FastF1** to acquire the data, **Hadoop/HDFS and MapReduce** for big-data storage and aggregation, **Apache Spark** for data preparation and analytics, a **simple machine-learning model and strategy evaluation logic** for recommendations, and an interactive **Plotly Dash** dashboard. The system should run locally in an Ubuntu VM.

These are high-level intentions, not a locked implementation design. We will decide detailed architecture, models, schemas, priorities, and development steps together.

## How to start working with me
First, confirm your understanding of the **problem, user experience, and project goals**. Help me shape a realistic first version before writing significant code. Do not assume the detailed implementation is already decided.
