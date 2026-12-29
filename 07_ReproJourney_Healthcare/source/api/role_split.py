"""Three entrances, three addresses: patient, clinician and auditor each get their own host name and only see their own pages and endpoints.

    patient    http://localhost:8000/             (any host that is not one of the two below, e.g. 127.0.0.1 or a LAN address)
    clinician  http://clinician.localhost:8000/   (a host that starts with "clinician.")
    auditor    http://audit.localhost:8000/       (a host that starts with "audit.")

All three are served by the same backend and database, so what a role does for another one (a patient sends a summary, the clinician replies,
the auditor reads the log) works exactly as before. What changes is what each address will answer: asking one host for another role's page or
endpoint gets a plain 404, and so do the developer pages (/docs, /agent/run ...) unless DEBUG_ROUTES=1.

This separates the entrances; it is not network isolation. Behind one server process the real protection stays the tokens (clinician and
auditor) and the patient login. In production the three host names would sit behind separate proxies or ports.
`*.localhost` resolves to this computer in Chrome, Edge and Firefox; Safari and some other tools need a hosts-file entry.
"""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from config import settings

PATIENT, CLINICIAN, AUDITOR = "patient", "clinician", "auditor"

# What each host may ask for. A prefix matches itself and anything below it ("/app" matches "/app/js/main.js" but not "/application").
_COMMON = ("/shared", "/health", "/demo/status")
ALLOWED = {
    PATIENT: _COMMON + ("/portal", "/app", "/auth", "/users", "/pending", "/chat", "/upload", "/confirm", "/reject", "/cancel", "/profile", "/demo/new-user"),
    CLINICIAN: _COMMON + ("/clinician-app", "/clinician", "/demo/login"),
    AUDITOR: _COMMON + ("/audit-app", "/audit", "/demo/login"),
}
# "/" on each host is that role's own entrance
ENTRANCE = {PATIENT: "/portal/", CLINICIAN: "/clinician-app/", AUDITOR: "/audit-app/"}
# developer-only paths: closed on every host unless DEBUG_ROUTES=1
DEBUG_ONLY = ("/docs", "/redoc", "/openapi.json", "/agent", "/agents", "/debug")


def site_of(host: str | None) -> str:
    name = (host or "").split(":")[0].strip().lower()
    if name.startswith("clinician."):
        return CLINICIAN
    if name.startswith("audit."):
        return AUDITOR
    return PATIENT


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def _not_found() -> JSONResponse:
    return JSONResponse({"detail": "Not found"}, status_code=404)


async def role_split(request: Request, call_next):
    site = site_of(request.headers.get("host"))
    request.state.site = site
    if not settings.role_split:
        return await call_next(request)
    path = request.url.path
    if path == "/":
        request.scope["path"] = ENTRANCE[site]          # each host's front door
        request.scope["raw_path"] = ENTRANCE[site].encode()
        return await call_next(request)
    if _under(path, DEBUG_ONLY):
        if not settings.debug_routes or site != PATIENT:
            return _not_found()
        return await call_next(request)
    if not _under(path, ALLOWED[site]):
        return _not_found()
    return await call_next(request)
