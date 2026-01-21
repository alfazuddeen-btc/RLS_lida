import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import os
import io
import pandas as pd
import logging
import uuid
import jwt
from datetime import datetime, timedelta
from functools import wraps
from typing import Optional
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import create_engine, inspect, text
from dotenv import load_dotenv
from openai import OpenAI

os.environ["LLMX_CACHE_DIR"] = ""
os.environ["DISKCACHE_DIR"] = ""

from lida import Manager, llm
from lida.components.goal import Goal

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

JWT_SECRET = os.getenv('JWT_SECRET', 'Alfazuddeen')
JWT_ALGORITHM = 'HS256'
DB_URL = "postgresql://app_user:test123@localhost:5434/lida"

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
chart_cache = {}
engine = create_engine(DB_URL)
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

lida = Manager(
    text_gen=llm(
        "openai",
        model="gpt-4o-mini",
        api_key=os.getenv("OPENAI_API_KEY"),
    )
)
class TokenData(BaseModel):
    user_id: str
    user_role: str
    department: Optional[str] = None
    team_id: Optional[str] = None

def create_token(user_id: str, user_role: str, department: str = None, team_id: str = None) -> str:
    payload = {
        'user_id': user_id,
        'user_role': user_role,
        'department': department,
        'team_id': team_id,
        'exp': datetime.utcnow() + timedelta(hours=24),
        'iat': datetime.utcnow()
    }
    token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)
    return token

def verify_token(token: str) -> TokenData:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return TokenData(**payload)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

# def token_required(f):
#     @wraps(f)
#     async def decorated(authorization: str = Header(None), *args, **kwargs):
#         if not authorization:
#             raise HTTPException(status_code=401, detail="Missing authorization header")
#
#         try:
#             scheme, token = authorization.split(" ")
#             if scheme.lower() != "bearer":
#                 raise HTTPException(status_code=401, detail="Invalid authorization scheme")
#         except ValueError:
#             raise HTTPException(status_code=401, detail="Invalid authorization header format")
#
#         user = verify_token(token)
#         return await f(user, *args, **kwargs)
#
#     return decorated

class RLSQueryExecutor:
    def __init__(self, connection_string: str):
        self.connection_string = connection_string

    def execute_with_rls(
            self,
            query: str,
            user_id: str,
            user_role: str,
            department: str = None,
            team_id: str = None
    ) -> pd.DataFrame:
        try:
            conn = engine.raw_connection()
            cursor = conn.cursor()
            cursor.execute("SET app.user_id = %s", (user_id,))
            cursor.execute("SET app.user_role = %s", (user_role,))

            if department:
                cursor.execute("SET app.department = %s", (department,))
            else:
                cursor.execute("SET app.department = ''")

            if team_id:
                cursor.execute("SET app.team_id = %s", (team_id,))
            else:
                cursor.execute("SET app.team_id = ''")
            df = pd.read_sql(query, conn)

            cursor.close()
            conn.close()

            return df

        except Exception as e:
            logger.error(f"RLS Query execution error: {str(e)}")
            raise Exception(f"Database error: {str(e)}")

rls_executor = RLSQueryExecutor(DB_URL)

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
                "content": "You are a SQL expert. Generate ONLY a safe SELECT SQL query. Do not use CTEs or complex subqueries."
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

def execute_lida_code(code: str, df: pd.DataFrame) -> bytes:
    namespace = {
        "data": df,
        "pd": pd,
        "plt": plt,
        "sns": __import__("seaborn", fromlist=["seaborn"]),
    }
    exec(code, namespace)

    buf = io.BytesIO()
    plt.savefig(buf, format="png", dpi=100, bbox_inches="tight")
    plt.close("all")

    buf.seek(0)
    return buf.getvalue()

@app.get("/")
def health():
    return {"status": "LIDA backend with RLS running"}

@app.post("/auth/login")
def login(credentials: dict):
    user_id = credentials.get('user_id')
    password = credentials.get('password')

    if not user_id or not password:
        raise HTTPException(status_code=400, detail="Missing credentials")

    try:
        conn = engine.raw_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id, role, department, team_id FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()
        cursor.close()
        conn.close()

        if not user:
            raise HTTPException(status_code=401, detail="Invalid credentials")

        user_id, user_role, department, team_id = user
        token = create_token(user_id, user_role, department, team_id)

        return {
            'token': token,
            'user_id': user_id,
            'user_role': user_role,
            'department': department,
            'team_id': team_id
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Login error: {str(e)}")
        raise HTTPException(status_code=500, detail="Login failed")

@app.post("/query")
async def query(req: dict, authorization: str = Header(None)):
    try:
        try:
            if not authorization:
                logger.error("No authorization header provided")
                raise HTTPException(status_code=401, detail="Missing authorization header")
            logger.info(f"Authorization header: {authorization[:50]}...")
            if authorization.startswith("Bearer "):
                token = authorization[7:]  
                token = authorization
            logger.info(f"Token to verify: {token[:50]}...")
            user = verify_token(token)
            logger.info(f"Token verified for user: {user.user_id}")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Token parsing error: {str(e)}")
            raise HTTPException(status_code=401, detail=f"Invalid token: {str(e)}")

        prompt = req.get('prompt', '')
        if not prompt.strip():
            raise HTTPException(status_code=400, detail="Prompt cannot be empty")

        logger.info(f"User {user.user_id} ({user.user_role}) - Query: {prompt}")
        sql = prompt_to_sql(prompt)
        df = rls_executor.execute_with_rls(
            sql,
            user_id=user.user_id,
            user_role=user.user_role,
            department=user.department,
            team_id=user.team_id
        )

        if df.empty:
            raise HTTPException(status_code=400, detail="No data returned for this query")

        logger.info(f"Data fetched: {len(df)} rows")
        summary = lida.summarize(df)
        chart_types = {
            "scatter": "scatter plot",
            "bar": "bar chart",
            "pie": "pie chart",
            "line": "line chart",
            "histogram": "histogram",
            "heatmap": "heatmap",
            "box": "box plot",
            "area": "area chart"
        }

        prompt_lower = prompt.lower()
        found_charts = [chart_name for keyword, chart_name in chart_types.items() if keyword in prompt_lower]

        import re
        chart_count_match = re.search(r'(\d+)\s*charts?', prompt_lower)

        if found_charts:
            goals = []
            data_question = prompt
            for keyword in chart_types.keys():
                data_question = data_question.lower().replace(keyword, "").strip()

            for chart in found_charts:
                goals.append(Goal(
                    question=f"{data_question} using {chart}",
                    visualization="",
                    rationale=f"User requested: {chart}"
                ))
        elif chart_count_match:
            num_charts = int(chart_count_match.group(1))
            goals = lida.goals(summary, n=num_charts)
            logger.info(f"Generating {num_charts} charts")
        else:
            goals = lida.goals(summary, n=1)
        charts_data = []
        for goal in goals:
            try:
                logger.info(f"Generating chart for: {goal.question}")
                charts = lida.visualize(summary, goal, library="seaborn")

                if not charts:
                    continue

                image_bytes = execute_lida_code(charts[0].code, df)
                logger.info(f"Generated PNG ({len(image_bytes)} bytes)")

                charts_data.append({
                    "title": goal.question,
                    "image": image_bytes
                })
            except Exception as e:
                logger.error(f"Chart generation failed: {str(e)}")
                continue

        if not charts_data:
            raise HTTPException(status_code=500, detail="No charts generated")
        session_id = str(uuid.uuid4())
        chart_cache[session_id] = charts_data

        return {
            "query": prompt,
            "session_id": session_id,
            "user": {
                "id": user.user_id,
                "role": user.user_role
            },
            "row_count": len(df),
            "charts": [
                {
                    "title": c["title"],
                    "url": f"/stream/{session_id}/{i}"
                }
                for i, c in enumerate(charts_data)
            ]
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Query failed")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/stream/{session_id}/{chart_index}")
def stream_chart(session_id: str, chart_index: int):
    if session_id not in chart_cache:
        raise HTTPException(status_code=404, detail="Session not found")

    charts = chart_cache[session_id]
    if chart_index >= len(charts):
        raise HTTPException(status_code=404, detail="Chart not found")

    return StreamingResponse(
        io.BytesIO(charts[chart_index]["image"]),
        media_type="image/png",
        headers={"Content-Disposition": f"inline; filename=chart_{chart_index}.png"}
    )

@app.get("/api/user/profile")
async def get_profile(authorization: str = Header(None)):
    try:
        scheme, token = authorization.split(" ")
        user = verify_token(token)
        return {
            "success": True,
            "user": user.dict()
        }
    except (ValueError, AttributeError):
        raise HTTPException(status_code=401, detail="Invalid authorization header")
    except HTTPException:
        raise