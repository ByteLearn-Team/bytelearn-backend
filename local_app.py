"""Run the existing HTML client and API together on loopback only."""

from contextlib import closing
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
import accounts, study
from textbooks import connect, STATE

load_dotenv(STATE / "settings.env")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
)
app.include_router(accounts.routes)
app.include_router(study.routes)


with closing(connect()) as db:
    accounts.setup(db)
UI = Path(__file__).resolve().parent.parent / "bytelearn-frontend"
app.mount("/vendor", StaticFiles(directory=UI / "vendor"), name="vendor")


@app.middleware("http")
async def privacy(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        return JSONResponse({"detail": "Invalid origin"}, 403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    if not request.url.path.startswith("/vendor/") and not request.url.path.endswith(
        (".png", ".css", ".js")
    ):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def root():
    return RedirectResponse("/welcome.html")


@app.get("/{filename}")
def page(filename: str):
    if filename not in {
        p.name
        for p in UI.iterdir()
        if p.suffix in (".html", ".png", ".css", ".js") and p.is_file()
    }:
        raise HTTPException(404)
    return FileResponse(UI / filename)
