"""The door through which the client portal reads the finished files for "My documents". It only reads."""
from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from app import door

KEY = "FERNHAVEN_CORE_ADMIN_KEY_PORTAL"


def add(app, tool, key):
    @app.get("/link/documents")
    def documents(request: Request):
        return JSONResponse({"documents": tool.documents.all()}) if door.fits(request, key) else PlainTextResponse("", 401)

    @app.get("/link/documents/{number}")
    def document(request: Request, number: str):
        if not door.fits(request, key):
            return PlainTextResponse("", 401)
        file = tool.documents.file(number)
        return Response(file, media_type="application/pdf") if file else PlainTextResponse("", 404)
