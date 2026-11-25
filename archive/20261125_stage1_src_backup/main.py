from fastapi import FastAPI

app = FastAPI(title="Paper Company API", version="0.1.0")


@app.get("/api/v1/health")
def health() -> dict:
    return {"status": "ok"}
