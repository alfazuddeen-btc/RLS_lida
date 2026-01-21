import matplotlib

matplotlib.use("Agg")
import os
import io
import pandas as pd
import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import create_engine, inspect
from dotenv import load_dotenv
from openai import OpenAI

# Disable caching before importing LIDA
os.environ["LLMX_CACHE_DIR"] = ""
os.environ["DISKCACHE_DIR"] = ""

from lida import Manager, llm
from lida.components.goal import Goal

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory chart storage (no disk!)
chart_cache = {}

engine = create_engine("postgresql://postgres:123@localhost:5434/lida")
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

lida = Manager(
    text_gen=llm(
        "openai",
        model="gpt-4o-mini",
        api_key=os.getenv("OPENAI_API_KEY"),
    )
)


class PromptRequest(BaseModel):
    prompt: str


def get_schema() -> str:
    inspector = inspect(engine)
    tables = inspector.get_table_names()

    schema_info = "Available tables:\n"
    for table in tables:
        columns = inspector.get_columns(table)
        col_names = ", ".join(col["name"] for col in columns)
        schema_info += f"- {table}: {col_names}\n"

    return schema_info


def prompt_to_sql(prompt: str) -> str:
    schema = get_schema()

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {
                "role": "system",
                "content": "You are a SQL expert. Generate ONLY a safe SELECT SQL query."
            },
            {
                "role": "user",
                "content": f"{schema}\n\nQuestion: {prompt}\n\nReturn only SQL."
            },
        ],
    )

    sql = response.choices[0].message.content.strip()
    sql = sql.replace("```sql", "").replace("```", "").strip()

    if not sql.lower().startswith("select"):
        raise ValueError("Only SELECT queries are allowed")

    logger.info(f"Generated SQL: {sql}")
    return sql


def extract_chart_types(prompt: str) -> list[str]:
    prompt_lower = prompt.lower()

    chart_keywords = {
        "bar": "bar chart",
        "histogram": "histogram",
        "scatter": "scatter plot",
        "line": "line chart",
        "area": "area chart",
        "pie": "pie chart",
        "box": "box plot",
        "violin": "violin plot",
        "heatmap": "heatmap",
    }

    found = []
    for keyword, chart_name in chart_keywords.items():
        if keyword in prompt_lower:
            found.append(chart_name)

    return list(set(found))


@app.get("/")
def health():
    return {"status": "LIDA backend running"}


@app.post("/query")
def query(req: PromptRequest):
    try:
        if not req.prompt.strip():
            return JSONResponse({"error": "Prompt cannot be empty"}, status_code=400)

        sql = prompt_to_sql(req.prompt)
        df = pd.read_sql(sql, engine)

        if df.empty:
            return JSONResponse({"error": "No data returned"}, status_code=400)

        # Summarize data using LIDA API
        summary = lida.summarize(df)

        chart_types = extract_chart_types(req.prompt)

        goals = []
        if chart_types:
            for ct in chart_types:
                goals.append(
                    Goal(
                        question=f"Create a {ct}",
                        visualization=ct,
                        rationale=f"User requested a {ct}"
                    )
                )
        else:
            goals = lida.goals(summary, n=2)

        charts_data = []

        for idx, goal in enumerate(goals):
            try:
                # Use LIDA API to directly generate visualization
                charts = lida.visualize(summary, goal, library="seaborn")

                if not charts or len(charts) == 0:
                    logger.warning(f"No charts generated for goal: {goal.question}")
                    continue

                # Get image directly from LIDA's visualization object
                chart_image = charts[0]

                # Handle different raster formats
                image_bytes = None

                if hasattr(chart_image, 'raster'):
                    raster = chart_image.raster

                    if isinstance(raster, bytes):
                        image_bytes = raster
                    elif isinstance(raster, str):
                        # It's a filepath, read it
                        try:
                            with open(raster, 'rb') as f:
                                image_bytes = f.read()
                            logger.info(f"Read image from file: {raster}")
                        except Exception as e:
                            logger.error(f"Could not read file: {raster} - {str(e)}")
                            continue

                if image_bytes:
                    charts_data.append({
                        "title": goal.question,
                        "image": image_bytes
                    })
                    logger.info(f"Successfully processed chart: {goal.question}")

            except Exception as e:
                logger.error(f"Error processing chart for goal {goal.question}: {str(e)}")
                import traceback
                logger.error(traceback.format_exc())
                continue

        if not charts_data:
            return JSONResponse({"error": "No charts could be generated"}, status_code=500)

        # Store charts in memory cache with unique ID
        import uuid
        session_id = str(uuid.uuid4())
        chart_cache[session_id] = charts_data

        # Return response with chart URLs (streaming endpoints)
        return {
            "query": req.prompt,
            "session_id": session_id,
            "charts": [
                {
                    "title": c["title"],
                    "url": f"/stream/{session_id}/{i}"
                }
                for i, c in enumerate(charts_data)
            ]
        }

    except Exception as e:
        logger.exception("Query failed")
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/stream/{session_id}/{chart_index}")
def stream_chart(session_id: str, chart_index: int):
    """Stream chart image directly (no encoding, no files)"""
    if session_id not in chart_cache:
        return JSONResponse({"error": "Session not found"}, status_code=404)

    charts = chart_cache[session_id]
    if chart_index >= len(charts):
        return JSONResponse({"error": "Chart not found"}, status_code=404)

    image_bytes = charts[chart_index]["image"]

    return StreamingResponse(
        io.BytesIO(image_bytes),
        media_type="image/png",
        headers={"Content-Disposition": f"inline; filename=chart_{chart_index}.png"}
    )